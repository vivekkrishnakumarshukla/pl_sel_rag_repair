package core;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;

public class DatabaseClient {
    public String findUserStatus(String userId) throws Exception {
        Connection connection = DriverManager.getConnection("jdbc:postgresql://db-host:5432/appdb", "app_user", "secret");
        PreparedStatement statement = connection.prepareStatement("select status from users where id = ?");
        statement.setString(1, userId);
        ResultSet resultSet = statement.executeQuery();
        if (resultSet.next()) {
            return resultSet.getString("status");
        }
        return "UNKNOWN";
    }
}
