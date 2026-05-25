package com.example.tests;

import com.example.pages.LoginPage;
import com.example.pages.InventoryPage;
import org.testng.Assert;
import org.testng.annotations.DataProvider;
import org.testng.annotations.Test;

public class LoginTest extends BaseTest {

    @DataProvider(name = "validLoginData")
    public Object[][] validLoginData() {
        return yamlDataProvider("users.valid");
    }

    @DataProvider(name = "invalidLoginData")
    public Object[][] invalidLoginData() {
        return yamlDataProvider("users.invalid");
    }

    @Test(dataProvider = "validLoginData")
    public void validUserCanLogin(String username, String password) {
        LoginPage loginPage = new LoginPage(driver);
        InventoryPage inventoryPage = new InventoryPage(driver);

        loginPage.open(baseUrl);
        loginPage.login(username, password);

        Assert.assertEquals(inventoryPage.getPageTitle(), "Products");
    }

    @Test(dataProvider = "invalidLoginData")
    public void invalidUserCannotLogin(String username, String password, String expectedError) {
        LoginPage loginPage = new LoginPage(driver);

        loginPage.open(baseUrl);
        loginPage.enterUsername(username);
        loginPage.enterPassword(password);
        loginPage.clickLogin();

        Assert.assertTrue(loginPage.getErrorMessage().contains(expectedError));
    }
}
